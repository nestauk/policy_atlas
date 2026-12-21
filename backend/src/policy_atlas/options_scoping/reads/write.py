"""The writer pattern: one call writes the sections; code checks and stores them.

Used for the baseline, and later for an option's page and the report. The
caller assembles the writer's messages and names the expected sections; the
writer returns a wire with ``sections: list[Section]``
(:mod:`~policy_atlas.options_scoping.reads.written_prompt`). Then:

1. The section keys must be exactly the expected list, in order; otherwise one
   more call (``call_with_retry``), then the step fails. A call that failed
   (a timeout, a lost connection) is not sent again here: the client has
   already retried it, and the runner reruns the failed step once. The one
   exception is a streamed answer that went silent part-way, which the client
   does not resend: the writer call is sent once more. The repair call is
   never sent again on a failure.
2. Each citation (``D3F9A2C1 L120-134``) is resolved to the document and to
   the chunks its lines touch. A citation that does not resolve, or spans more
   lines than one ``read_lines`` call returns, is dropped. A
   ``sourced`` or ``counted`` sentence left with no citation fails.
3. Number check, by code: every number in a ``sourced`` sentence must appear in
   its cited lines (see :func:`numbers_in` and :func:`number_in_text`).
4. The built grounding judge, unchanged, once for each section, over the
   ``sourced`` and ``counted`` sentences only, reading the cited chunks' text.
   ``own`` sentences are stored but never sent; the judge's list of uncited
   assertions is not stored.
5. One repair call for every failed sentence, with its cited lines and the
   text of the sentences just before and after it in its section; steps 2 to
   4 run again on the repaired sentences only. A sentence the repair returns
   with empty text is removed (its place closed up) and counted
   (``removed_by_repair``). What still fails is stored and flagged.
6. Stored as one ``artefact`` with one ``block`` for each section: each
   sentence is a span. A ``sourced`` or ``counted`` sentence carries a
   ``citation`` annotation with one ``citation`` row for each chunk its cited
   lines touch (the quote is that chunk's part of the lines); an ``own``
   sentence carries a ``reasoning`` annotation. Each section's summary is
   checked by the built summary judge before it is marked verified. The
   summaries the judge failed with a reason go to one repair call (on the
   repair step) with their section's sentences, and each repaired summary is
   judged once more; what still fails, or was not returned, stays failed.
   A headline (when the writer gives one) is judged the same way, as a
   summary of the key findings, with the same one repair; one that still
   fails is not kept.

**How a flag is stored.** A failed sentence's annotation payload has
``flagged: true``, ``flags`` (any of ``no_citation``, ``numbers``, ``judge``,
``not_checked``) and ``verdict: "unsupported_mis_cited"`` with a plain
``rationale``: the same verdict field the grounding judge writes for Evidence
search, which the artefact read model returns as the claim's
``grounding_tier`` and the frontend already shows. The judge's own verdict is
kept beside it as ``judge_verdict``.
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol, cast

import structlog
from openai.types.responses import EasyInputMessageParam
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core import tracing
from policy_atlas.core.hashing import content_hash
from policy_atlas.core.prompt_fields import scrub_nul, scrub_nul_deep
from policy_atlas.core.schema import (
    addressable_unit,
    annotation,
    artefact,
    block,
    chunk,
    citation,
    source_snapshot,
)
from policy_atlas.core.usage import UsageAccumulator, UsageResult
from policy_atlas.evidence_search.synthesis.grounding_judge import (
    JUDGE_MODEL,
    JUDGE_PROMPT_VERSION,
    GroundingJudgeBackend,
    JudgeResponseWire,
    build_envelope,
)
from policy_atlas.evidence_search.synthesis.section_prompt import SummaryJudgeWire
from policy_atlas.options_scoping.model_calls import call_with_retry
from policy_atlas.options_scoping.reads.handles import document_handle, resolve_handle
from policy_atlas.options_scoping.reads.limits import READ_LINES_MAX
from policy_atlas.options_scoping.reads.lines import (
    LINE_POLICY,
    ChunkPart,
    DocumentText,
    chunks_for_range,
    document_metadata,
    load_document,
    render_lines,
)
from policy_atlas.options_scoping.reads.reads_backend import ReadsBackend
from policy_atlas.options_scoping.reads.repair_prompt import (
    SUMMARY_REPAIR_PROMPT_VERSION,
    WRITTEN_REPAIR_MAX_OUTPUT_TOKENS,
    WRITTEN_REPAIR_PROMPT_VERSION,
    SummaryRepairWire,
    WrittenRepairWire,
    build_summary_repair_messages,
    build_written_repair_messages,
)
from policy_atlas.options_scoping.reads.written_prompt import Section, Sentence
from policy_atlas.runtime.step_io import StepIO

log = structlog.get_logger()

#: Opens a short read connection.
Read = Callable[[], AbstractContextManager[Connection]]

#: Judge and summary-judge calls one write makes at once.
JUDGE_WIDTH = 12

#: This writer's judge envelope: Evidence search's, with each cited chunk's
#: document ``title``, ``year`` and ``publisher`` (null when not known).
SCOPING_ENVELOPE_VERSION = "scoping_envelope_v1"

_CITE = re.compile(r"^\s*(D[0-9A-F]{8})\s+L(\d{1,7})(?:\s*[-–—]\s*L?(\d{1,7}))?\s*$", re.I)

# A number as a writer writes it: digits with optional thousands commas and
# decimals, not inside a word or a code ("PM2", "B12"), not an ordinal ("2nd").
# The lookahead also refuses a following digit, so a refused ordinal ("95th")
# cannot match its leading digits ("9") instead. A year range (``2016/2017``,
# after :func:`_full_years`) is one number.
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9.,])(?:(?:19|20)\d{2}/(?:19|20)\d{2}|\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
    r"(?![0-9]|[.,][0-9]|st\b|nd\b|rd\b|th\b)"
)
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
# Thousands set apart by spaces ("129 893"), also across a wrapped line.
_SPACED_THOUSANDS = re.compile(r"(?<![\d.])\d{1,3}(?:[ \u00a0\u2009\u202f\n]{1,2}\d{3})+(?![\d.])")
_MIDDLE_DOT = re.compile(r"(?<=\d)·(?=\d)")
# A year range: "2016/17" or "2016/2017", or an academic or financial year
# written "2022-23"; "2008-2012" stays two years.
_YEAR_RANGE = re.compile(r"(?<![\d.])((?:19|20)\d{2})(?:/(\d{4}|\d{2})|[-–](\d{2}))(?!\d)")
# A year-group name: its number is a label, not a figure ("Year 6", "Primary 1").
_YEAR_GROUP = re.compile(r"\b(Year|Primary|P|Reception) ?\d{1,2}(?!\d|[.,]\d)")
_MONTH = (
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
)
_DAY = r"(?:0?[1-9]|[12]\d|3[01])"
# Numbers that carry no quantity, removed before the figures are found, in order.
_NOT_FIGURES = (
    # A day of the month next to a month name: "1 April", "April 1".
    re.compile(rf"(?<![\d.,]){_DAY}(?=\s+{_MONTH}\b)"),
    re.compile(rf"\b{_MONTH}\s+{_DAY}(?!\d|[.,:]\d|\s*%)"),
    # An age or age band: "aged 4 to 5", "ages 10–11", "aged 16+", "aged 16 and over".
    re.compile(
        r"\b[Aa](?:ged?|ges)\s+\d{1,3}(?:\s*(?:[-–]|to|and)\s*\d{1,3})?"
        r"(?:\s*\+|\s+(?:and|or)\s+(?:over|under|older|above))?(?!\d|\.\d|%)"
    ),
    # "10-11-year-olds", "5 year olds", "11-year-old".
    re.compile(r"(?<![\d.,])\d{1,3}(?:\s*(?:[-–]|to)\s*\d{1,3})?[- ]years?[- ]olds?\b"),
    # "under 18s", "under-5s", "over 65s".
    re.compile(r"\b(?:[Uu]nder|[Oo]ver)[- ]\d{1,2}s\b"),
    # A clock time: "9pm", "5.30 pm", "17:30" (two-digit hours, so a ratio "3:1" stays).
    re.compile(r"(?<![\d.,])\d{1,2}(?:[.:][0-5]\d)?\s?(?i:am|pm)(?![A-Za-z0-9])"),
    re.compile(r"(?<![\d.,:])(?:[01]\d|2[0-3]):[0-5]\d(?![\d:])"),
    # A calendar year standing alone, or a year range written in full by
    # _full_years: no thousands comma, decimal, currency sign, percent or scale word.
    # shortcut: a count of 1900 to 2099 written with no comma ("2000 pupils") reads as
    # a year and is not checked; tell a count from a year by its noun if that matters.
    re.compile(
        r"(?<![A-Za-z0-9.,£$€])(?<![£$€] )(?:19|20)\d{2}(?:/(?:19|20)\d{2})?"
        r"(?![0-9]|[.,][0-9]|\s?%|\s?per ?cent|\s*(?:thousand|million|billion|bn|m|k)\b)"
    ),
)
_ANY_NUMBER = re.compile(r"(?<![0-9.])\d+(?:\.\d+)?(?![0-9])")


def _full_years(text: str) -> str:
    """Write every year range in full: ``2016/17`` and ``2016-17`` become ``2016/2017``."""

    def full(match: re.Match[str]) -> str:
        first, second = match.group(1), match.group(2) or match.group(3)
        if len(second) == 2:
            century = int(first[:2]) + (1 if int(second) < int(first[2:]) else 0)
            second = f"{century}{second}"
        return f"{first}/{second}"

    return _YEAR_RANGE.sub(full, text)


class SummaryJudge(Protocol):
    """The built summary judge (any synthesis backend)."""

    def judge_summary(
        self, *, summary: str, detail: dict[str, Any]
    ) -> UsageResult[SummaryJudgeWire]:
        """Judge one summary against its section's stored detail."""
        ...


class _HasSections(Protocol):
    sections: list[Section]


def _sections_of(reply: BaseModel) -> list[Section]:
    return cast(_HasSections, reply).sections


class WriteFailed(RuntimeError):
    """The writer call failed, or gave no reply with the expected sections after its retry."""


def numbers_in(text: str) -> list[str]:
    """The figures a sentence states, normalised for the number check.

    Only a number that carries a quantity is a figure. A number that carries
    none (each pattern of ``_NOT_FIGURES``: years, days of the month, ages,
    clock times) is not a figure and is not checked. Percentages, money,
    counts (``2,019 pupils``), decimals and ratios stay figures.

    Normalisation: thousands commas are removed (``12,500`` is ``12500``); a
    percent sign or a currency sign is not part of the number (``12%`` checks
    ``12``); a scale word stays a word (``1.2 million`` checks ``1.2``, so the
    cited lines must give ``1.2`` too); an ordinal (``2nd``) and digits inside a
    word or code (``PM2``) are not numbers. A middle-dot decimal (``1·002``) is
    read as ``1.002``; the number of a year-group name (``Year 6``,
    ``Primary 1``, ``P1``, ``Reception 2``) is a label and is not checked.

    Args:
        text: The sentence.

    Returns:
        Each figure once, in order.
    """
    text = _full_years(_MIDDLE_DOT.sub(".", text))
    text = _YEAR_GROUP.sub(lambda match: match.group(1), text)
    for pattern in _NOT_FIGURES:
        text = pattern.sub(" ", text)
    found: list[str] = []
    for match in _NUMBER.finditer(text):
        number = match.group(0).replace(",", "")
        if number not in found:
            found.append(number)
    return found


def number_in_text(number: str, text: str) -> bool:
    """Whether a normalised number appears in a text, normalised the same way.

    Args:
        number: A number from :func:`numbers_in`.
        text: The cited lines.

    The text's own number forms count: spaced thousands (``129 893``, also
    across a wrapped line), a middle-dot decimal and a short or full year
    range. A number with decimals is also found where the text gives the same
    value with fewer places (``10.0`` against ``10``) or more places that round
    to it (``0.96`` against ``0.961``). A whole number is never found by
    rounding (``24`` is not found in ``24.1``).

    Returns:
        True when the text gives the number (``12`` is not found in ``12.5``
        or ``120``).
    """
    plain = _MIDDLE_DOT.sub(".", _THOUSANDS.sub("", text))
    if "/" in number:
        plain = _full_years(plain)  # a range checks ranges; a lone year keeps its old reading
    joined = _SPACED_THOUSANDS.sub(lambda match: re.sub(r"\s", "", match.group(0)), plain)
    exact = re.compile(rf"(?<![0-9.]){re.escape(number)}(?![0-9]|\.[0-9])")
    if any(exact.search(form) for form in (plain, joined)):
        return True
    if "." not in number or "/" in number:
        return False
    wanted = Decimal(number)
    places = len(number.split(".")[1])
    for form in (plain, joined):
        for match in _ANY_NUMBER.finditer(form):
            given = match.group(0)
            given_places = len(given.split(".")[1]) if "." in given else 0
            if given_places < places and Decimal(given) == wanted:
                return True  # the sentence pads the lines' figure: 10.0 for 10
            quantum = Decimal(1).scaleb(-places)
            if given_places > places and (
                Decimal(given).quantize(quantum, rounding=ROUND_HALF_UP) == wanted
            ):
                return True  # the sentence rounds the lines' figure: 0.96 for 0.961
    return False


#: The summary-job key of the headline, apart from every section's index.
_HEADLINE = -1


def _clean(text: str) -> str:
    return " ".join(scrub_nul(text).split())


@dataclass(frozen=True)
class _Cite:
    written: str
    tss_id: uuid.UUID
    line_from: int
    line_to: int
    parts: tuple[ChunkPart, ...]
    lines: str
    plain: str


@dataclass
class _Sentence:
    sid: str
    text: str
    kind: str
    written_cites: list[str]
    cites: list[_Cite] = field(default_factory=list)
    dropped: int = 0
    numbers_missing: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    judge_verdict: str | None = None
    judge_rationale: str | None = None
    weakly_grounded: bool = False
    judge_io_ref: str | None = None
    repaired: bool = False
    span: tuple[int, int] | None = None

    @property
    def checked(self) -> bool:
        return self.kind in ("sourced", "counted")

    @property
    def marked(self) -> bool:
        """Stored as a citation claim: checked, or flagged though the repair made it own."""
        return self.checked or bool(self.flags)


@dataclass
class _Item:
    form: str
    groups: list[list[_Sentence]]
    step: str | None = None


@dataclass(frozen=True)
class WrittenSection:
    """One stored section.

    Attributes:
        key: The section's key.
        heading: Its heading.
        role: ``key_findings`` or ``standard``.
        block_id: Its block.
        summary: The verified summary, or ``None``.
        summary_status: ``verified``, ``failed``, or ``None`` when none was written.
        paragraph_steps: For each stored paragraph of the block, in order, the
            ``step`` the writer gave it (``None`` when it gave none).
    """

    key: str
    heading: str
    role: str
    block_id: uuid.UUID
    summary: str | None
    summary_status: str | None
    paragraph_steps: tuple[str | None, ...] = ()

    def spec(self) -> dict[str, Any]:
        """The section as the artefact read model reads it from a section list.

        Returns:
            ``title``, ``role``, ``key``, ``block_id`` (text) and ``summary_status``.
        """
        return {
            "title": self.heading,
            "role": self.role,
            "key": self.key,
            "block_id": str(self.block_id),
            "summary_status": self.summary_status,
        }


@dataclass(frozen=True)
class WriteResult[W: BaseModel]:
    """What a write stored.

    Attributes:
        artefact_id: The artefact.
        emission: The writer's reply as checked (before repairs), for fields
            beside the sections.
        sections: The stored sections, in order.
        counts: ``sentences`` by kind, ``quotes`` (citation rows), ``flagged``,
            ``repair_asked``, ``repaired``, ``removed_by_repair``, ``cites_dropped``,
            ``numbers_not_found``,
            ``judge_calls``, ``summaries`` by status (``verified``, ``failed``) with
            ``repair_asked`` and ``repaired`` for the summary repair, and
            ``missing`` (sections after the first written with no summary);
            ``headline_failed`` (1 when a headline was written and not kept).
        usage_totals: Token usage of the writer, both repairs and both judges.
        headline: The headline as verified, or ``None`` (none asked for, or
            it failed its check).
    """

    artefact_id: uuid.UUID
    emission: W
    sections: list[WrittenSection]
    counts: dict[str, Any]
    usage_totals: dict[str, int]
    headline: str | None = None


class _Writer:
    """One write's state: the documents it has loaded and the sentences.

    Each lookup reads on a short connection of its own (``read``), so no
    connection is held between the write's model calls.
    """

    def __init__(
        self,
        read: Read,
        *,
        task_id: uuid.UUID,
        held: Collection[uuid.UUID] | None,
    ) -> None:
        self.read = read
        self.task_id = task_id
        self.held = held
        self._handles: dict[str, uuid.UUID | None] = {}
        self._documents: dict[uuid.UUID, DocumentText | None] = {}
        self._chunk_facts: dict[uuid.UUID, tuple[str, str]] = {}

    def resolve(self, written: str) -> _Cite | None:
        match = _CITE.match(written)
        if match is None:
            return None
        handle = match.group(1).upper()
        first = int(match.group(2))
        last = int(match.group(3) or match.group(2))
        if last - first + 1 > READ_LINES_MAX:
            return None
        if handle not in self._handles:
            with self.read() as conn:
                self._handles[handle] = resolve_handle(
                    conn, task_id=self.task_id, handle=handle, held=self.held
                )
        tss_id = self._handles[handle]
        if tss_id is None:
            return None
        if tss_id not in self._documents:
            with self.read() as conn:
                self._documents[tss_id] = load_document(
                    conn, task_id=self.task_id, task_source_snapshot_id=tss_id
                )
        document = self._documents[tss_id]
        if document is None:
            return None
        try:
            parts = chunks_for_range(document, first, last)
        except ValueError:
            return None
        if not parts:
            return None
        return _Cite(
            written=f"{handle} L{first}-{last}",
            tss_id=tss_id,
            line_from=first,
            line_to=last,
            parts=tuple(parts),
            lines=render_lines(document.lines[first - 1 : last]),
            plain="\n".join(line.text for line in document.lines[first - 1 : last]),
        )

    def chunk_content(self, cite: _Cite, chunk_id: uuid.UUID) -> str:
        """The full text of one chunk a citation touches."""
        document = self._documents[cite.tss_id]
        if document is None:
            raise RuntimeError("a resolved citation names a document that did not load")
        return document.contents[chunk_id]

    def chunk_facts(self, chunk_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, tuple[str, str]]:
        """Each chunk's segmentation policy and its snapshot's text basis."""
        todo = [cid for cid in chunk_ids if cid not in self._chunk_facts]
        if todo:
            with self.read() as conn:
                rows = conn.execute(
                    select(
                        chunk.c.chunk_id, chunk.c.segmentation_policy, source_snapshot.c.text_basis
                    )
                    .join(
                        source_snapshot,
                        source_snapshot.c.source_snapshot_id == chunk.c.source_snapshot_id,
                    )
                    .where(chunk.c.chunk_id.in_(todo))
                ).all()
            for row in rows:
                self._chunk_facts[row.chunk_id] = (row.segmentation_policy, row.text_basis)
        return {cid: self._chunk_facts[cid] for cid in chunk_ids if cid in self._chunk_facts}

    def check_citations(self, sentence: _Sentence) -> None:
        """Steps 2 and 3: resolve the citations and check the numbers."""
        sentence.cites, sentence.dropped = [], 0
        sentence.flags, sentence.numbers_missing = [], []
        if not sentence.checked:
            return
        for written in sentence.written_cites:
            cite = self.resolve(written)
            if cite is None:
                sentence.dropped += 1
            else:
                sentence.cites.append(cite)
        if not sentence.cites:
            sentence.flags.append("no_citation")
            return
        if sentence.kind == "sourced":
            cited = "\n".join(cite.plain for cite in sentence.cites)
            sentence.numbers_missing = [
                number for number in numbers_in(sentence.text) if not number_in_text(number, cited)
            ]
            if sentence.numbers_missing:
                sentence.flags.append("numbers")


def resolve_cites(
    conn: Connection,
    *,
    task_id: uuid.UUID,
    cites: Sequence[str],
    held: Collection[uuid.UUID] | None,
) -> list[dict[str, Any]]:
    """Resolve written citations (``D3F9A2C1 L120-134``) as a sentence's are resolved.

    For text stored beside the sentences, such as a table row's cites: a
    citation that does not resolve is left out.

    Args:
        conn: Open connection.
        task_id: The task.
        cites: The written citations.
        held: The documents a citation may name; ``None`` for every document
            of the task.

    Returns:
        ``document`` (the handle), ``task_source_snapshot_id``, ``line_from``
        and ``line_to`` for each citation that resolves, in order.
    """
    writer = _Writer(lambda: nullcontext(conn), task_id=task_id, held=held)
    resolved = [writer.resolve(_clean(written)) for written in cites]
    return [
        {
            "document": document_handle(cite.tss_id),
            "task_source_snapshot_id": str(cite.tss_id),
            "line_from": cite.line_from,
            "line_to": cite.line_to,
        }
        for cite in resolved
        if cite is not None
    ]


def cited_prose(conn: Connection, block_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Each stored block's text, with each checked sentence's citations after it.

    How a later writer reads an earlier written output: a ``sourced`` or
    ``counted`` sentence is followed by its stored citations in the form a
    writer cites (``[D3F9A2C1 L120-134; ...]``), so it can cite the same lines.
    An ``own`` sentence stays as written.

    Args:
        conn: Open connection.
        block_ids: The blocks.

    Returns:
        Block id → its text with citations; a block not found is left out.
    """
    if not block_ids:
        return {}
    ids = list(block_ids)
    texts = {
        row.block_id: scrub_nul(row.content or "")
        for row in conn.execute(
            select(block.c.block_id, block.c.content).where(block.c.block_id.in_(ids))
        )
    }
    inserts: dict[uuid.UUID, list[tuple[int, str]]] = {}
    for row in conn.execute(
        select(annotation.c.block_id, annotation.c.payload, addressable_unit.c.locator)
        .join(addressable_unit, addressable_unit.c.unit_id == annotation.c.unit_id)
        .where(annotation.c.block_id.in_(ids))
        .where(annotation.c.annotation_type == "citation")
    ):
        cites = (row.payload or {}).get("cites") or []
        written = "; ".join(
            f"{cite['document']} L{cite['line_from']}-{cite['line_to']}" for cite in cites
        )
        if written and isinstance(row.locator, dict) and "end" in row.locator:
            inserts.setdefault(row.block_id, []).append((int(row.locator["end"]), f" [{written}]"))
    for block_id, marks in inserts.items():
        text = texts.get(block_id)
        if text is None:
            continue
        for end, mark in sorted(marks, reverse=True):
            text = text[:end] + mark + text[end:]
        texts[block_id] = text
    return texts


#: The most flagged sentences a later writer is given, to bound its prompt.
FLAGGED_SENTENCE_LIMIT = 40


def flagged_sentences(conn: Connection, block_ids: Collection[uuid.UUID]) -> list[str]:
    """The text of the stored sentences that failed a check, newest first.

    How a later writer learns what it must not restate: a sentence whose
    annotation is ``flagged`` (see "How a flag is stored" above).

    Args:
        conn: Open connection.
        block_ids: The blocks of the earlier texts.

    Returns:
        At most :data:`FLAGGED_SENTENCE_LIMIT` sentences, the most recent first.
    """
    if not block_ids:
        return []
    rows = conn.execute(
        select(addressable_unit.c.content)
        .join(annotation, annotation.c.unit_id == addressable_unit.c.unit_id)
        .where(annotation.c.block_id.in_(list(block_ids)))
        .where(annotation.c.payload["flagged"].as_boolean().is_(True))
        .order_by(annotation.c.created_at.desc(), annotation.c.annotation_id)
        .limit(FLAGGED_SENTENCE_LIMIT)
    ).scalars()
    return [text for text in (_clean(row or "") for row in rows) if text]


def _layout(section: Section, counter: list[int]) -> list[_Item]:
    def sentence(item: Sentence) -> _Sentence | None:
        text = _clean(item.text)
        if not text:
            return None
        counter[0] += 1
        return _Sentence(
            sid=f"S{counter[0]}",
            text=text,
            kind=item.kind,
            written_cites=[_clean(cite) for cite in item.cites] if item.kind != "own" else [],
        )

    items: list[_Item] = []
    for paragraph in section.paragraphs:
        raw_groups = paragraph.bullets if paragraph.form == "bullets" else [paragraph.sentences]
        groups = [
            [s for s in (sentence(item) for item in group) if s is not None]
            for group in raw_groups
        ]
        groups = [group for group in groups if group]
        if groups:
            items.append(_Item(paragraph.form, groups, paragraph.step))
    return items


def _prose(items: Sequence[_Item]) -> str:
    """Join a section's items into its block text and set each sentence's span.

    Paragraphs and sub-headings are separated by a blank line; a bullet list is
    one ``- `` line for each bullet, the form the report renderer shows as a list.
    """
    text = ""
    for item_index, item in enumerate(items):
        if item_index:
            text += "\n\n"
        for group_index, group in enumerate(item.groups):
            if item.form == "bullets":
                text += ("\n" if group_index else "") + "- "
            for sentence_index, sentence in enumerate(group):
                if sentence_index:
                    text += " "
                sentence.span = (len(text), len(text) + len(sentence.text))
                text += sentence.text
    return text


def _sentences(items: Sequence[_Item]) -> list[_Sentence]:
    return [sentence for item in items for group in item.groups for sentence in group]


def _envelope(
    writer: _Writer,
    *,
    judged: Sequence[_Sentence],
    everyone: Sequence[_Sentence],
    prose: str,
    intent: str,
    heading: str,
) -> dict[str, Any]:
    contents: dict[uuid.UUID, str] = {}
    owners: dict[uuid.UUID, uuid.UUID] = {}
    for s in judged:
        for cite in s.cites:
            for part in cite.parts:
                contents[part.chunk_id] = writer.chunk_content(cite, part.chunk_id)
                owners[part.chunk_id] = cite.tss_id
    facts = writer.chunk_facts(contents)
    # The judge sees each chunk's document as the first read's "THE DOCUMENT" line names it.
    with writer.read() as conn:
        metadata = document_metadata(
            conn, task_id=writer.task_id, ids=sorted(set(owners.values()), key=str)
        )

    def known(cid: uuid.UUID, key: str) -> Any:
        value = metadata.get(owners[cid], {}).get(key)
        return value if value not in (None, "") else None

    envelope = build_envelope(
        claims=[
            {
                "claim_id": s.sid,
                "claim_type": "chunk",
                "text": s.text,
                "citations": [
                    {"chunk_id": str(part.chunk_id), "quote": part.text}
                    for cite in s.cites
                    for part in cite.parts
                ],
            }
            for s in judged
        ],
        chunks=[
            {
                "chunk_record_id": str(cid),
                "segmentation_policy": facts.get(cid, ("", ""))[0],
                "text_basis": facts.get(cid, ("", ""))[1],
                "title": known(cid, "title"),
                "year": known(cid, "year"),
                "publisher": known(cid, "publisher_org"),
                "content": contents[cid],
            }
            for cid in sorted(contents, key=str)
        ],
        section_prose=prose,
        span_map=[
            {"claim_id": s.sid, "start": s.span[0], "end": s.span[1]}
            for s in everyone
            if s.span is not None
        ],
        intent=intent,
        section_focus=heading,
    )
    envelope["envelope_version"] = SCOPING_ENVELOPE_VERSION
    return envelope


def _apply_verdicts(
    judged: Sequence[_Sentence], response: JudgeResponseWire, envelope: dict[str, Any]
) -> None:
    by_id = {verdict.claim_id: verdict for verdict in response.verdicts}
    io_ref = content_hash(
        json.dumps(
            {"envelope": envelope, "verdicts": response.model_dump(mode="json")},
            sort_keys=True,
            ensure_ascii=False,
        )
    )
    for sentence in judged:
        verdict = by_id.get(sentence.sid)
        if verdict is None:
            sentence.flags.append("not_checked")
            continue
        sentence.judge_verdict = verdict.verdict
        sentence.judge_rationale = scrub_nul(verdict.rationale)
        sentence.weakly_grounded = verdict.weakly_grounded
        sentence.judge_io_ref = io_ref
        if verdict.verdict == "unsupported_mis_cited":
            sentence.flags.append("judge")


def _judge(
    writer: _Writer,
    judge: GroundingJudgeBackend,
    sections: Sequence[tuple[str, list[_Item]]],
    *,
    only: set[str] | None,
    intent: str,
    usage: UsageAccumulator,
) -> int:
    """Step 4 for each section, side by side; returns the calls made."""
    jobs: list[tuple[list[_Sentence], dict[str, Any]]] = []
    for heading, items in sections:
        everyone = _sentences(items)
        judged = [
            s
            for s in everyone
            if s.checked and s.cites and "no_citation" not in s.flags
            and (only is None or s.sid in only)
        ]
        if judged:
            envelope = _envelope(
                writer,
                judged=judged,
                everyone=everyone,
                prose=_prose(items),
                intent=intent,
                heading=heading,
            )
            jobs.append((judged, envelope))
    if not jobs:
        return 0
    with ThreadPoolExecutor(max_workers=JUDGE_WIDTH, thread_name_prefix="written-judge") as pool:
        futures = [
            tracing.submit_with_context(pool, judge.judge_block, envelope) for _, envelope in jobs
        ]
        for (judged, envelope), future in zip(jobs, futures, strict=True):
            response, call_usage = future.result()
            usage.add(call_usage)
            _apply_verdicts(judged, response, envelope)
    return len(jobs)


def _why(sentence: _Sentence) -> str:
    reasons: list[str] = []
    if "no_citation" in sentence.flags:
        reasons.append("None of its citations names a passage with line numbers.")
    if "numbers" in sentence.flags:
        reasons.append(
            "These figures are not in the cited lines: "
            + ", ".join(sentence.numbers_missing)
            + "."
        )
    if "judge" in sentence.flags:
        reasons.append(
            "The cited lines do not support it as written: " + (sentence.judge_rationale or "")
        )
    if "not_checked" in sentence.flags:
        reasons.append("Its check returned no verdict.")
    return " ".join(reasons)


def _neighbours(items: Sequence[_Item]) -> dict[str, tuple[str | None, str | None]]:
    """Each sentence's id to the text of the sentences before and after it in its section."""
    order = _sentences(items)
    return {
        s.sid: (
            order[i - 1].text if i else None,
            order[i + 1].text if i + 1 < len(order) else None,
        )
        for i, s in enumerate(order)
    }


def _drop(items: list[_Item], removed: Collection[str]) -> None:
    """Take the removed sentences out of a section, and any bullet or item left empty."""
    for item in items:
        item.groups = [
            kept for group in item.groups if (kept := [s for s in group if s.sid not in removed])
        ]
    items[:] = [item for item in items if item.groups]


def _repair(
    writer: _Writer,
    failed: Sequence[_Sentence],
    *,
    neighbours: dict[str, tuple[str | None, str | None]],
    backend: ReadsBackend,
    step: str,
    usage: UsageAccumulator,
) -> tuple[set[str], set[str]]:
    """Step 5's one call; returns the ids it changed and the ids it emptied."""
    payload = [
        {
            "id": s.sid,
            "text": s.text,
            "kind": s.kind,
            "cites": s.written_cites,
            "why": _why(s),
            "cited_lines": [{"cite": cite.written, "lines": cite.lines} for cite in s.cites],
            "before": neighbours[s.sid][0],
            "after": neighbours[s.sid][1],
        }
        for s in failed
    ]
    messages = build_written_repair_messages(
        sentences_json=json.dumps(payload, ensure_ascii=False, indent=1)
    )
    outcome = call_with_retry(
        step,
        lambda: backend.structured(
            step=step,
            messages=messages,
            wire=WrittenRepairWire,
            max_output_tokens=WRITTEN_REPAIR_MAX_OUTPUT_TOKENS,
            prompt_version=WRITTEN_REPAIR_PROMPT_VERSION,
        ),
        lambda wire: wire,
        retry_errors=False,
        event="written_repair",
    )
    for call_usage in outcome.usages:
        usage.add(call_usage)
    if outcome.value is None:
        log.warning("written.repair_failed", sentences=len(failed))
        return set(), set()
    by_id = {s.sid: s for s in failed}
    changed: set[str] = set()
    removed: set[str] = set()
    for item in outcome.value.repaired:
        sentence = by_id.get(item.id)
        if sentence is None or item.id in changed or item.id in removed:
            continue
        text = _clean(item.sentence.text)
        if not text:
            removed.add(item.id)
            continue
        was_checked = sentence.checked
        sentence.text = text
        sentence.kind = item.sentence.kind
        sentence.written_cites = (
            [_clean(cite) for cite in item.sentence.cites] if sentence.kind != "own" else []
        )
        sentence.repaired = True
        sentence.judge_verdict = sentence.judge_rationale = sentence.judge_io_ref = None
        sentence.weakly_grounded = False
        writer.check_citations(sentence)
        if was_checked and not sentence.checked and numbers_in(text):
            # Made own, it still states a figure no cited line now backs: it stays flagged.
            sentence.numbers_missing = numbers_in(text)
            sentence.flags.append("numbers")
        changed.add(item.id)
    return changed, removed


def _payload(sentence: _Sentence) -> dict[str, Any]:
    if not sentence.marked:
        return {"kind": "own", "sentence_id": sentence.sid, "repaired": sentence.repaired}
    flagged = bool(sentence.flags)
    payload: dict[str, Any] = {
        "kind": sentence.kind,
        "sentence_id": sentence.sid,
        "cites": [
            {
                "document": document_handle(cite.tss_id),
                "task_source_snapshot_id": str(cite.tss_id),
                "line_from": cite.line_from,
                "line_to": cite.line_to,
            }
            for cite in sentence.cites
        ],
        "line_policy": LINE_POLICY,
        "cites_dropped": sentence.dropped,
        "numbers_not_found": sentence.numbers_missing,
        "repaired": sentence.repaired,
        "flagged": flagged,
        "flags": list(sentence.flags),
        "verdict": "unsupported_mis_cited" if flagged else sentence.judge_verdict,
        "rationale": _why(sentence) if flagged else sentence.judge_rationale,
        "weakly_grounded": sentence.weakly_grounded,
        "judge_verdict": sentence.judge_verdict,
        "judge_rationale": sentence.judge_rationale,
        "judge_io_ref": sentence.judge_io_ref,
    }
    if sentence.judge_verdict is not None:
        payload.update(
            judge_model=JUDGE_MODEL,
            judge_prompt_version=JUDGE_PROMPT_VERSION,
            envelope_version=SCOPING_ENVELOPE_VERSION,
        )
    return cast(dict[str, Any], scrub_nul_deep(payload))


def _block_rows(
    *,
    block_id: uuid.UUID,
    artefact_id: uuid.UUID,
    prose: str,
    sentences: Sequence[_Sentence],
    created_at: datetime,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """One section's block, its spans, their annotations and their citations, as rows."""
    block_row = {
        "block_id": block_id,
        "artefact_id": artefact_id,
        "content": prose,
        "content_hash": content_hash(prose),
        "created_at": created_at,
    }
    units: list[dict[str, Any]] = []
    annotations: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    for sentence in sentences:
        if sentence.span is None or prose[sentence.span[0] : sentence.span[1]] != sentence.text:
            raise RuntimeError("a sentence's span does not hold its text")
        unit_id, annotation_id = uuid.uuid4(), uuid.uuid4()
        units.append(
            {
                "unit_id": unit_id,
                "block_id": block_id,
                "unit_type": "text_span",
                "locator": {"start": sentence.span[0], "end": sentence.span[1]},
                "content": sentence.text,
                "created_at": created_at,
            }
        )
        annotations.append(
            {
                "annotation_id": annotation_id,
                "block_id": block_id,
                "unit_id": unit_id,
                "annotation_type": "citation" if sentence.marked else "reasoning",
                "payload": _payload(sentence),
                "created_at": created_at,
            }
        )
        seen: set[tuple[uuid.UUID, str]] = set()
        for cite in sentence.cites if sentence.checked else []:
            for part in cite.parts:
                if (part.chunk_id, part.text) in seen:
                    continue
                seen.add((part.chunk_id, part.text))
                citations.append(
                    {
                        "citation_id": uuid.uuid4(),
                        "annotation_id": annotation_id,
                        "chunk_id": part.chunk_id,
                        "quote": scrub_nul(part.text),
                        "verification_result": "pass",
                        "created_at": created_at,
                    }
                )
    return block_row, units, annotations, citations


def _summary_detail(
    heading: str, role: str, prose: str, sentences: Sequence[_Sentence]
) -> dict[str, Any]:
    annotations = []
    for sentence in sentences:
        payload = _payload(sentence)
        annotations.append(
            {
                "text": sentence.text,
                "annotation_type": "citation" if sentence.marked else "reasoning",
                "verdict": payload.get("verdict"),
                "flags": ["unsupported_mis_cited"] if payload.get("flagged") else [],
                "gap": None,
                "payload": payload,
            }
        )
    return {"title": heading, "role": role, "prose": prose, "epistemic_annotations": annotations}


def _judge_summaries(
    summary_judge: SummaryJudge,
    jobs: Sequence[tuple[int, str, dict[str, Any]]],
    usage: UsageAccumulator,
) -> dict[int, SummaryJudgeWire | None]:
    """Each written summary through the built summary judge; ``None`` for a failed call."""

    def one(summary: str, detail: dict[str, Any]) -> UsageResult[SummaryJudgeWire] | None:
        try:
            return summary_judge.judge_summary(summary=summary, detail=detail)
        except Exception as exc:  # noqa: BLE001 - one summary cannot fail the write
            log.warning("written.summary_judge_failed", error=type(exc).__name__)
            return None

    if not jobs:
        return {}
    verdicts: dict[int, SummaryJudgeWire | None] = {}
    with ThreadPoolExecutor(max_workers=JUDGE_WIDTH, thread_name_prefix="written-summary") as pool:
        futures = {
            index: tracing.submit_with_context(pool, one, summary, detail)
            for index, summary, detail in jobs
        }
        for index, future in futures.items():
            result = future.result()
            if result is not None:
                usage.add(result[1])
            verdicts[index] = result[0] if result is not None else None
    return verdicts


def _repair_summaries(
    items: Sequence[dict[str, Any]],
    *,
    backend: ReadsBackend,
    step: str,
    usage: UsageAccumulator,
) -> dict[str, str]:
    """One call for every failed summary; returns each returned key's new text."""
    messages = build_summary_repair_messages(
        summaries_json=json.dumps(list(items), ensure_ascii=False, indent=1)
    )
    outcome = call_with_retry(
        step,
        lambda: backend.structured(
            step=step,
            messages=messages,
            wire=SummaryRepairWire,
            max_output_tokens=WRITTEN_REPAIR_MAX_OUTPUT_TOKENS,
            prompt_version=SUMMARY_REPAIR_PROMPT_VERSION,
        ),
        lambda wire: wire,
        retry_errors=False,
        event="summary_repair",
    )
    for call_usage in outcome.usages:
        usage.add(call_usage)
    if outcome.value is None:
        log.warning("written.summary_repair_failed", summaries=len(items))
        return {}
    repaired: dict[str, str] = {}
    for item in outcome.value.repaired:
        repaired.setdefault(item.key, _clean(item.summary))
    return repaired


def write_sections[W: BaseModel](
    io: StepIO,
    *,
    task_id: uuid.UUID,
    capability_run_id: uuid.UUID | None,
    title: str,
    intent: str,
    sections: Sequence[tuple[str, str]],
    messages: list[EasyInputMessageParam],
    wire: type[W],
    step: str,
    repair_step: str,
    summary_repair_step: str,
    prompt_version: str,
    max_output_tokens: int,
    backend: ReadsBackend,
    judge: GroundingJudgeBackend,
    summary_judge: SummaryJudge,
    held: Collection[uuid.UUID] | None = None,
    check: Callable[[W], bool] | None = None,
    headline_of: Callable[[W], str] | None = None,
    title_of: Callable[[W], str] | None = None,
) -> WriteResult[W]:
    """Write, check, repair once and store one artefact of sections.

    No database connection is held through a model call: each lookup reads on
    a short connection, and the artefact, its blocks and their checked
    summaries are handed to the step's end, so a step stopped or failed
    part-way leaves no artefact behind.

    Args:
        io: The step's database access.
        task_id: The task.
        capability_run_id: The walk, stored on the artefact.
        title: The artefact's title, or its fallback when ``title_of`` is given.
        intent: The question, given to the grounding judge as context.
        sections: The expected sections, in order, as ``(key, heading)``. A
            section keyed ``key_findings`` takes that role in the report.
        messages: The writer's assembled messages.
        wire: The writer's reply model; it has ``sections: list[Section]``.
        step: The writer's route step.
        repair_step: The route step of the sentence repair call.
        summary_repair_step: The route step of the summary repair call.
        prompt_version: The writer's prompt version.
        max_output_tokens: The writer's token ceiling.
        backend: The reads model seam (writer and both repairs).
        judge: The built grounding judge.
        summary_judge: The built summary judge.
        held: The documents a citation may name; ``None`` for every document
            of the task.
        check: A further test of the reply beside its sections; a reply that
            fails it is malformed, like one with the wrong sections.
        headline_of: Reads the reply's headline, which is then judged as a
            summary of the key findings section; ``None`` for no headline.
        title_of: Reads the artefact's title from the reply; when it is empty
            after cleaning, ``title`` is kept.

    Returns:
        The stored artefact, its sections and its counts.

    Raises:
        WriteFailed: If the writer call failed, or no reply had the expected
            sections in order (and passed ``check``). A first reply in which
            a section after the first has no summary is asked for once more;
            the last reply is kept without it.
    """
    expected = [key for key, _ in sections]
    usage = UsageAccumulator()

    def in_order(reply: W) -> W | None:
        keys = [section.key for section in _sections_of(reply)]
        return reply if keys == expected and (check is None or check(reply)) else None

    def with_summaries(reply: W) -> W | None:
        # Every section but the first (the key findings) carries a summary.
        later = _sections_of(reply)[1:]
        return in_order(reply) if all(_clean(s.summary or "") for s in later) else None

    outcome = call_with_retry(
        step,
        lambda: backend.structured(
            step=step,
            messages=messages,
            wire=wire,
            max_output_tokens=max_output_tokens,
            prompt_version=prompt_version,
        ),
        with_summaries,
        final_check=in_order,
        retry_errors=False,
        event="written",
    )
    for call_usage in outcome.usages:
        usage.add(call_usage)
    if outcome.value is None:
        raise WriteFailed(
            f"the {step} call failed, or its reply did not hold the sections {expected} in order"
        )
    emission = outcome.value

    writer = _Writer(io.read, task_id=task_id, held=held)
    counter = [0]
    laid_out = [
        (heading, _layout(section, counter))
        for (_, heading), section in zip(sections, _sections_of(emission), strict=True)
    ]
    everyone = [s for _, items in laid_out for s in _sentences(items)]
    for sentence in everyone:
        writer.check_citations(sentence)
    judge_calls = _judge(writer, judge, laid_out, only=None, intent=intent, usage=usage)

    failed = [s for s in everyone if s.checked and s.flags]
    repaired: set[str] = set()
    removed: set[str] = set()
    if failed:
        neighbours = {
            sid: pair for _, items in laid_out for sid, pair in _neighbours(items).items()
        }
        repaired, removed = _repair(
            writer,
            failed,
            neighbours=neighbours,
            backend=backend,
            step=repair_step,
            usage=usage,
        )
        if removed:
            for _, items in laid_out:
                _drop(items, removed)
            everyone = [s for s in everyone if s.sid not in removed]
        if repaired:
            judge_calls += _judge(
                writer, judge, laid_out, only=repaired, intent=intent, usage=usage
            )

    created_at = datetime.now(UTC)
    artefact_id = uuid.uuid4()
    artefact_row = {
        "artefact_id": artefact_id,
        "task_id": task_id,
        "capability_run_id": capability_run_id,
        "title": (_clean(title_of(emission)) if title_of else "") or title,
        "created_at": created_at,
    }
    block_rows: list[tuple[dict[str, Any], list[Any], list[Any], list[Any]]] = []
    stored: list[tuple[str, str, str, uuid.UUID]] = []
    quotes = 0
    summary_jobs: list[tuple[int, str, dict[str, Any]]] = []
    written = _sections_of(emission)
    # Each summary job's key and heading for the repair call; the headline's
    # job is keyed apart from every section's index.
    labels: dict[int, tuple[str, str]] = {}
    for index, ((key, heading), (_, items)) in enumerate(zip(sections, laid_out, strict=True)):
        prose = _prose(items)
        section_sentences = _sentences(items)
        block_id = uuid.uuid4()
        rows = _block_rows(
            block_id=block_id,
            artefact_id=artefact_id,
            prose=prose,
            sentences=section_sentences,
            created_at=created_at,
        )
        block_rows.append(rows)
        quotes += len(rows[3])
        role = "key_findings" if key == "key_findings" else "standard"
        stored.append((key, heading, role, block_id))
        labels[index] = (key, heading)
        if role == "key_findings" and headline_of is not None:
            headline = _clean(headline_of(emission))
            if headline:
                labels[_HEADLINE] = ("headline", heading)
                summary_jobs.append(
                    (_HEADLINE, headline, _summary_detail(heading, role, prose, section_sentences))
                )
        summary = _clean(written[index].summary or "")
        if summary:
            summary_jobs.append(
                (index, summary, _summary_detail(heading, role, prose, section_sentences))
            )
    verdicts = _judge_summaries(summary_judge, summary_jobs, usage)
    passed = {index: v is not None and v.verdict == "pass" for index, v in verdicts.items()}
    summaries = {index: summary for index, summary, _ in summary_jobs}
    # A summary whose judge call failed has no reason to repair against; it stays failed.
    to_repair = [
        (index, detail, scrub_nul(verdict.reason))
        for index, _, detail in summary_jobs
        if (verdict := verdicts[index]) is not None
        and verdict.verdict == "fail"
        and verdict.reason.strip()
    ]
    summary_repaired = 0
    if to_repair:
        texts = _repair_summaries(
            [
                {
                    "key": labels[index][0],
                    "heading": labels[index][1],
                    "summary": summaries[index],
                    "why_it_failed": reason,
                    "sentences": [a["text"] for a in detail["epistemic_annotations"]],
                }
                for index, detail, reason in to_repair
            ],
            backend=backend,
            step=summary_repair_step,
            usage=usage,
        )
        rejudge = [
            (index, text, detail)
            for index, detail, _ in to_repair
            if (text := texts.get(labels[index][0]))
        ]
        rejudged = _judge_summaries(summary_judge, rejudge, usage)
        for index, text, _ in rejudge:
            if (verdict := rejudged[index]) is not None and verdict.verdict == "pass":
                summaries[index], passed[index] = text, True
                summary_repaired += 1
    result_sections: list[WrittenSection] = []
    for index, (key, heading, role, block_id) in enumerate(stored):
        status = None if index not in summaries else ("verified" if passed[index] else "failed")
        verified = summaries[index] if status == "verified" else None
        if status is not None:
            block_rows[index][0].update(summary=verified, summary_status=status)
        steps = tuple(item.step for item in laid_out[index][1])
        result_sections.append(
            WrittenSection(key, heading, role, block_id, verified, status, steps)
        )

    by_kind = {
        kind: sum(1 for s in everyone if s.kind == kind) for kind in ("sourced", "counted", "own")
    }
    counts: dict[str, Any] = {
        "sentences": by_kind,
        "quotes": quotes,
        "flagged": sum(1 for s in everyone if s.flags),
        "repaired": len(repaired),
        "repair_asked": len(failed),
        "removed_by_repair": len(removed),
        "cites_dropped": sum(s.dropped for s in everyone),
        "numbers_not_found": sum(len(s.numbers_missing) for s in everyone),
        "judge_calls": judge_calls,
        "summaries": {
            "verified": sum(1 for s in result_sections if s.summary_status == "verified"),
            "failed": sum(1 for s in result_sections if s.summary_status == "failed"),
            "repair_asked": len(to_repair),
            "repaired": summary_repaired,
            "missing": sum(1 for index in range(1, len(stored)) if index not in summaries),
        },
        "headline_failed": int(_HEADLINE in summaries and not passed[_HEADLINE]),
    }
    def store(conn: Connection) -> None:
        conn.execute(artefact.insert().values(**artefact_row))
        for block_row, unit_rows, annotation_rows, citation_rows in block_rows:
            conn.execute(block.insert().values(**block_row))
            if unit_rows:
                conn.execute(addressable_unit.insert(), unit_rows)
                conn.execute(annotation.insert(), annotation_rows)
            if citation_rows:
                conn.execute(citation.insert(), citation_rows)

    io.at_end(store)
    log.info("written.stored", step=step, artefact_id=str(artefact_id), **counts)
    return WriteResult(
        artefact_id=artefact_id,
        emission=emission,
        sections=result_sections,
        counts=counts,
        usage_totals=usage.payload(),
        headline=summaries[_HEADLINE] if passed.get(_HEADLINE) else None,
    )

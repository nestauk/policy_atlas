"""A document's text as numbered lines, computed from its stored chunks.

No whole-document text is stored: a document's text is its chunk rows. This
module joins them into numbered lines by one fixed rule, named by
:data:`LINE_POLICY` and stored on every read, so a later change of the rule
cannot silently move a cited line:

- the chunks are taken in sequence order;
- a heading held only in a chunk's locator (``heading_path``), not in its
  text, becomes its own line before that chunk's text, once, when the heading
  path changes; heading lines belong to no chunk;
- each chunk's text is split on newlines; a blank line gets no number;
- a line longer than :data:`LINE_WIDTH` characters is wrapped at a word
  boundary into several numbered lines (a single word longer than that is cut).

Every line of chunk text keeps its character offsets in the chunk, so a line
range maps back to the exact chunk text it covers (:func:`chunks_for_range`).

A line number only has meaning with the document it belongs to, so every
function here takes a :class:`DocumentText`, which carries its
``task_source_snapshot_id``.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from sqlalchemy import select
from sqlalchemy.engine import Connection

from policy_atlas.core.schema import chunk, source_snapshot, task_source_snapshot
from policy_atlas.evidence_search.extract.quote_verify import QuoteMatcher, build_basis

#: The name of the line rule above. Stored on every ``document_read`` row.
LINE_POLICY = "lines_v1"
#: The longest line before it is wrapped.
LINE_WIDTH = 200

TextKind = Literal["full text", "abstract only"]


class ChunkRow(Protocol):
    """What :func:`numbered_lines` reads from one chunk row."""

    chunk_id: uuid.UUID
    sequence: int
    content: str
    locator: Mapping[str, Any]


@dataclass(frozen=True)
class Line:
    """One numbered line.

    Attributes:
        number: The line number, from 1.
        text: The line's text as shown.
        chunk_id: The chunk the line lies in; ``None`` for a heading line.
        start: The line's start offset in the chunk's content (0 for a heading).
        end: The line's end offset in the chunk's content (0 for a heading).
    """

    number: int
    text: str
    chunk_id: uuid.UUID | None
    start: int
    end: int


@dataclass(frozen=True)
class ChunkPart:
    """The part of a line range that lies in one chunk.

    Attributes:
        chunk_id: The chunk.
        text: The chunk's own text that the range covers, exact.
    """

    chunk_id: uuid.UUID
    text: str


@dataclass(frozen=True)
class DocumentText:
    """One document of a task as numbered lines.

    Attributes:
        task_source_snapshot_id: The task's document row the lines belong to.
        snapshot_id: The snapshot whose chunks the lines were computed from.
        text_kind: ``"full text"`` or ``"abstract only"``.
        lines: The numbered lines, line ``n`` at index ``n - 1``.
        contents: Each chunk's full content, by chunk id.
    """

    task_source_snapshot_id: uuid.UUID
    snapshot_id: uuid.UUID
    text_kind: TextKind
    lines: tuple[Line, ...]
    contents: Mapping[uuid.UUID, str]


def _wrap(content: str, start: int, end: int) -> list[tuple[int, int]]:
    """Split ``content[start:end]`` into pieces of at most :data:`LINE_WIDTH` chars."""
    pieces: list[tuple[int, int]] = []
    while end - start > LINE_WIDTH:
        cut = content.rfind(" ", start + 1, start + LINE_WIDTH + 1)
        piece_end = cut if cut != -1 else start + LINE_WIDTH
        pieces.append((start, len(content[start:piece_end].rstrip()) + start))
        start = piece_end
        while start < end and content[start].isspace():
            start += 1
    if start < end:
        pieces.append((start, end))
    return pieces


def _heading_path(locator: Mapping[str, Any]) -> list[str]:
    path = locator.get("heading_path")
    if not isinstance(path, list):
        return []
    return [str(h).strip() for h in path if isinstance(h, str) and h.strip()]


def numbered_lines(chunks: Sequence[ChunkRow]) -> tuple[Line, ...]:
    """Number a document's lines from its chunk rows, by :data:`LINE_POLICY`.

    Args:
        chunks: The chunk rows of one snapshot, in any order.

    Returns:
        The numbered lines, line ``n`` at index ``n - 1``.
    """
    lines: list[Line] = []

    def add(text: str, chunk_id: uuid.UUID | None, start: int, end: int) -> None:
        lines.append(Line(len(lines) + 1, text, chunk_id, start, end))

    previous_path: list[str] = []
    for row in sorted(chunks, key=lambda c: c.sequence):
        content = row.content
        path = _heading_path(row.locator or {})
        if path != previous_path:
            first = next((ln.strip() for ln in content.split("\n") if ln.strip()), "")
            same = 0
            while same < min(len(path), len(previous_path)) and path[same] == previous_path[same]:
                same += 1
            for heading in path[same:]:
                if heading == first:
                    continue  # the heading is in the text already
                for a, b in _wrap(heading, 0, len(heading)):
                    add(heading[a:b], None, 0, 0)
            previous_path = path
        offset = 0
        for raw in content.split("\n"):
            raw_start, offset = offset, offset + len(raw) + 1
            stripped = raw.strip()
            if not stripped:
                continue
            start = raw_start + (len(raw) - len(raw.lstrip()))
            end = start + len(stripped)
            for a, b in _wrap(content, start, end):
                add(content[a:b], row.chunk_id, a, b)
    return tuple(lines)


def render_lines(lines: Sequence[Line]) -> str:
    """Render lines as the models read them: ``"12| text"`` on each line.

    Args:
        lines: The lines to show.

    Returns:
        The numbered text.
    """
    return "\n".join(f"{line.number}| {line.text}" for line in lines)


def _check_range(document: DocumentText, line_from: int, line_to: int) -> None:
    if not 1 <= line_from <= line_to <= len(document.lines):
        raise ValueError(
            f"line range {line_from}-{line_to} is outside 1-{len(document.lines)}"
        )


def chunks_for_range(document: DocumentText, line_from: int, line_to: int) -> list[ChunkPart]:
    """Map a line range to each chunk it touches, with that chunk's part of the text.

    A range that crosses a chunk boundary gives one part for each chunk.
    Heading lines belong to no chunk and give no part.

    Args:
        document: The document the range belongs to.
        line_from: The first line, from 1.
        line_to: The last line, inclusive.

    Returns:
        One part for each chunk the range touches, in document order.

    Raises:
        ValueError: If the range is empty or outside the document.
    """
    _check_range(document, line_from, line_to)
    spans: dict[uuid.UUID, list[int]] = {}
    for line in document.lines[line_from - 1 : line_to]:
        if line.chunk_id is None:
            continue
        span = spans.setdefault(line.chunk_id, [line.start, line.end])
        span[0], span[1] = min(span[0], line.start), max(span[1], line.end)
    return [ChunkPart(cid, document.contents[cid][a:b]) for cid, (a, b) in spans.items()]


def lines_quote(lines: Sequence[Line], line_from: int, line_to: int) -> str | None:
    """Return the words of lines ``line_from`` to ``line_to``, as one quote.

    Args:
        lines: The lines, numbered from 1, such as the part of a document sent.
        line_from: The first line.
        line_to: The last line.

    Returns:
        The lines joined with one space, with runs of whitespace made one
        space; ``None`` when the range is outside ``lines`` or runs backwards.
    """
    if not 1 <= line_from <= line_to <= len(lines):
        return None
    return " ".join(" ".join(line.text for line in lines[line_from - 1 : line_to]).split())


def quote_lines(lines: Sequence[Line], quote: str) -> tuple[int, int] | None:
    """Return the line range a quote is found on.

    Args:
        lines: The lines to search, such as a document's or the part of it sent.
        quote: The quoted words.

    Returns:
        ``(line_from, line_to)`` of the lines the match touches, or ``None``
        when the quote is not found.
    """
    if not quote.strip():
        return None
    # Each line is its own segment, so a match's spans name the lines it touches.
    basis = build_basis([(str(line.number), line.text) for line in lines])
    match = QuoteMatcher(basis).find(quote)
    numbers = [int(span.chunk_id) for span in match.spans if span.chunk_id is not None]
    if match.status == "failed" or not numbers:
        return None
    return min(numbers), max(numbers)


def document_text(
    *,
    task_source_snapshot_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    text_kind: TextKind,
    chunks: Sequence[ChunkRow],
) -> DocumentText:
    """Build a :class:`DocumentText` from one snapshot's chunk rows.

    Args:
        task_source_snapshot_id: The task's document row.
        snapshot_id: The snapshot the chunks belong to.
        text_kind: ``"full text"`` or ``"abstract only"``.
        chunks: The snapshot's chunk rows.

    Returns:
        The document as numbered lines.
    """
    return DocumentText(
        task_source_snapshot_id=task_source_snapshot_id,
        snapshot_id=snapshot_id,
        text_kind=text_kind,
        lines=numbered_lines(chunks),
        contents={row.chunk_id: row.content for row in chunks},
    )


def load_documents(
    conn: Connection, *, task_id: uuid.UUID, task_source_snapshot_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, DocumentText]:
    """Load documents of one task as numbered lines, choosing each chunk set by link.

    The full-text snapshot when the row links one; else the row's own snapshot,
    which is an abstract (an acquired envelope) or, for an uploaded document
    (also when it reached the task through inherit), a full text. Its
    ``text_basis`` says which.

    Args:
        conn: Open connection.
        task_id: The task; a row of another task is never returned.
        task_source_snapshot_ids: The task's document rows to load.

    Returns:
        Each found document by its ``task_source_snapshot_id``.
    """
    if not task_source_snapshot_ids:
        return {}
    tss = task_source_snapshot
    rows = conn.execute(
        select(
            tss.c.task_source_snapshot_id,
            tss.c.full_text_snapshot_id,
            tss.c.source_snapshot_id,
            source_snapshot.c.text_basis,
        )
        .join(source_snapshot, source_snapshot.c.source_snapshot_id == tss.c.source_snapshot_id)
        .where(tss.c.task_id == task_id)
        .where(tss.c.task_source_snapshot_id.in_(list(task_source_snapshot_ids)))
    ).all()
    picked: dict[uuid.UUID, tuple[uuid.UUID, TextKind]] = {}
    for row in rows:
        if row.full_text_snapshot_id is not None:
            picked[row.task_source_snapshot_id] = (row.full_text_snapshot_id, "full text")
        else:
            kind: TextKind = "full text" if row.text_basis == "full_text" else "abstract only"
            picked[row.task_source_snapshot_id] = (row.source_snapshot_id, kind)
    by_snapshot: dict[uuid.UUID, list[Any]] = {snap: [] for snap, _ in picked.values()}
    for chunk_row in conn.execute(
        select(chunk.c.chunk_id, chunk.c.source_snapshot_id, chunk.c.sequence,
               chunk.c.content, chunk.c.locator)
        .where(chunk.c.source_snapshot_id.in_(list(by_snapshot)))
    ):
        by_snapshot[chunk_row.source_snapshot_id].append(chunk_row)
    return {
        tss_id: document_text(
            task_source_snapshot_id=tss_id,
            snapshot_id=snap,
            text_kind=kind,
            chunks=by_snapshot[snap],
        )
        for tss_id, (snap, kind) in picked.items()
    }


def document_metadata(
    conn: Connection, *, task_id: uuid.UUID, ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Return each document's stored source metadata.

    Args:
        conn: Open connection.
        task_id: The task.
        ids: The ``task_source_snapshot_id`` values.

    Returns:
        The metadata of each document found, by id.
    """
    if not ids:
        return {}
    rows = conn.execute(
        select(task_source_snapshot.c.task_source_snapshot_id, source_snapshot.c.metadata)
        .join(
            source_snapshot,
            source_snapshot.c.source_snapshot_id == task_source_snapshot.c.source_snapshot_id,
        )
        .where(task_source_snapshot.c.task_id == task_id)
        .where(task_source_snapshot.c.task_source_snapshot_id.in_(ids))
    ).all()
    return {row.task_source_snapshot_id: dict(row.metadata or {}) for row in rows}


def load_document(
    conn: Connection, *, task_id: uuid.UUID, task_source_snapshot_id: uuid.UUID
) -> DocumentText | None:
    """Load one document of a task as numbered lines (see :func:`load_documents`).

    Args:
        conn: Open connection.
        task_id: The task.
        task_source_snapshot_id: The task's document row.

    Returns:
        The document, or ``None`` when the task holds no such row.
    """
    return load_documents(
        conn, task_id=task_id, task_source_snapshot_ids=[task_source_snapshot_id]
    ).get(task_source_snapshot_id)
